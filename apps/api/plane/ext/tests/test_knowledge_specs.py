# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Every item has a spec: how it gets one, when it is baselined, when it closes, and where it shows."""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest import mock

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from plane.bgtasks.issue_activities_task import issue_activity
from plane.bgtasks.workspace_seed_task import workspace_seed
from plane.db.models import (
    APIToken,
    DeployBoard,
    DraftIssue,
    Intake,
    IntakeIssue,
    Issue,
    IssueActivity,
    ProjectMember,
    State,
    User,
    Workspace,
    WorkspaceMember,
)
from plane.ext.knowledge import specs
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.models import Doc, Entry, Revision
from plane.ext.models import CustomProperty
from plane.ext.provenance import record_provenance
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.helpers import results, run_in_threads

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 1, 5, 9, 0, tzinfo=dt_timezone.utc)


@pytest.fixture
def worker(clients):
    """The activity task runs as it is sent, as a worker would run it."""

    def run(*args, kwargs=None, headers=None, **options):
        issue_activity.apply(kwargs={**(kwargs or options), "notification": False}, headers=headers or {})

    with (
        mock.patch.object(issue_activity, "delay", side_effect=run),
        mock.patch.object(issue_activity, "apply_async", side_effect=run),
    ):
        yield clients


@pytest.fixture
def states(project):
    """Names that say nothing about their group."""
    groups = {"ready": "unstarted", "doing": "started", "stuck": "started", "shipped": "completed", "gone": "cancelled"}
    made = {
        key: State.objects.create(name=f"State {i}", project=project, workspace=project.workspace, group=group)
        for i, (key, group) in enumerate(groups.items())
    }
    return SimpleNamespace(todo=State.objects.get(project=project, name="Todo"), **made)


def spec(issue):
    return Doc.objects.get(kind="spec", issue=issue)


def move(issue, new, at, old="current"):
    """Save the item's new state and run the hook on the row for it, dated `at`."""
    old = issue.state if old == "current" else old
    Issue.objects.filter(pk=issue.pk).update(state=new)
    issue.refresh_from_db()
    return tell(issue, at, field="state", old_identifier=old and old.pk, new_identifier=new.pk)


def tell(issue, at, verb="updated", **fields):
    row = IssueActivity.objects.create(
        issue=issue, project=issue.project, workspace=issue.workspace, verb=verb, epoch=at.timestamp(), **fields
    )
    record_provenance([row])
    return row


def revise(issue, at, body="Said."):
    """An applied revision of the item's spec, with an entry."""
    doc = spec(issue)
    Entry.objects.create(doc=doc, kind="behaviour", section="Behaviour", body=body)
    return Revision.objects.create(
        workspace=issue.workspace,
        doc=doc,
        issue=issue,
        address=str(doc.address),
        status="applied",
        reason="Because.",
        decided_at=at,
    )


# every way an item is created


def created(response, *keys):
    assert response.status_code in (200, 201), response.content
    data = response.json()
    for key in keys:
        data = data[key]
    return data


@pytest.fixture
def ways(worker, project, workspace, create_user, url, v1):
    project.intake_view = True
    project.save()
    intake = Intake.objects.create(name="In", project=project, workspace=workspace, is_default=True)
    board = DeployBoard.objects.create(
        entity_name="project", entity_identifier=project.id, project=project, workspace=workspace, intake=intake
    )
    body, wrapped = {"name": "New"}, {"issue": {"name": "New"}}
    session, key = worker.session, worker.api_key

    def draft():
        made = DraftIssue.objects.create(name="New", project=project, workspace=workspace)
        DraftIssue.objects.filter(pk=made.pk).update(created_by=create_user)  # save() drops it
        path = f"/api/workspaces/{workspace.slug}/draft-to-issue/{made.id}/"
        return created(session.post(path, {**body, "project_id": str(project.id)}, format="json"), "id")

    space = f"/api/public/anchor/{board.anchor}/intakes/{intake.id}/intake-issues/"
    return {
        "web": lambda: created(session.post(url("issues/"), body, format="json"), "id"),
        "web epic": lambda: created(session.post(url("epics/"), body, format="json"), "id"),
        "web intake": lambda: created(session.post(url("intake-issues/"), wrapped, format="json"), "issue", "id"),
        "draft": draft,
        "space intake": lambda: created(session.post(space, wrapped, format="json"), "id"),
        "v1 and the MCP": lambda: created(key.post(v1("work-items/"), body, format="json"), "id"),
        "v1 issues": lambda: created(key.post(v1("issues/"), body, format="json"), "id"),
        "v1 epic": lambda: created(key.post(v1("epics/"), body, format="json"), "id"),
        "v1 intake": lambda: created(key.post(v1("intake-issues/"), wrapped, format="json"), "issue"),
    }


@pytest.mark.parametrize(
    "way",
    [
        "web",
        "web epic",
        "web intake",
        "draft",
        "space intake",
        "v1 and the MCP",
        "v1 issues",
        "v1 epic",
        "v1 intake",
    ],
)
def test_an_item_created_this_way_has_a_spec_before_anyone_reads_it(ways, way):
    pk = ways[way]()
    doc = Doc.objects.get(issue_id=pk["id"] if isinstance(pk, dict) else pk)
    assert (doc.kind, doc.status, doc.baseline_id, doc.baselined_at) == ("spec", "draft", None, None)


def test_a_seeded_item_gets_its_spec_on_first_read(clients, create_user):
    """The seed task writes no activity, so nothing tells the hook."""
    space = Workspace.objects.create(name="Fresh", slug="fresh", owner=create_user)
    WorkspaceMember.objects.create(workspace=space, member=create_user, role=20)
    with mock.patch("plane.bgtasks.workspace_seed_task.issue_activity", create=True):
        workspace_seed.apply(args=[str(space.id)])
    item = Issue.objects.filter(workspace=space).first()
    assert item is not None and not Doc.objects.exists()
    ProjectMember.objects.get_or_create(project=item.project, member=create_user, defaults={"role": 20})
    path = f"/api/workspaces/{space.slug}/knowledge/docs/"
    response = clients.session.get(path, {"address": f"{item.project.identifier}-{item.sequence_id}/spec"})
    assert response.status_code == 200, response.content
    assert spec(item).status in ("draft", "closed")


# lazy creation


@pytest.fixture
def knowledge(clients, workspace):
    return lambda tail: f"/api/v1/workspaces/{workspace.slug}/knowledge/{tail}"


def test_any_use_of_a_missing_spec_creates_it(clients, normal, v1, knowledge):
    address = f"EP-{normal.sequence_id}/spec"
    get = clients.api_key.get
    add = {"op": "add", "kind": "behaviour", "section": "Behaviour", "body": "Opens."}
    uses = [
        (200, lambda: get(knowledge("docs/"), {"address": address})),
        (404, lambda: get(knowledge("entries/"), {"address": f"{address}#B1"})),
        (200, lambda: get(knowledge("cited-by/"), {"address": address})),
        (200, lambda: get(v1(f"work-items/{normal.id}/"), {"fields": "spec"})),
        (
            201,
            lambda: clients.api_key.post(
                knowledge("revisions/"), {"address": address, "reason": "Why.", "operations": [add]}, format="json"
            ),
        ),
    ]
    for status, use in uses:
        Doc.all_objects.all().delete()  # not the soft delete, which keeps the row
        response = use()
        assert response.status_code == status, response.content
        assert spec(normal).status == "draft"


def test_a_design_is_not_created_by_reading_it(clients, normal, knowledge):
    response = clients.api_key.get(knowledge("docs/"), {"address": f"EP-{normal.sequence_id}/design"})
    assert response.status_code == 404 and not Doc.objects.exists()


def outsider(workspace, name="outsider"):
    user = User.objects.create(email=f"{name}@plane.so", username=name)
    WorkspaceMember.objects.create(workspace=workspace, member=user, role=15, is_active=True)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=APIToken.objects.create(user=user, workspace=workspace, label="t").token)
    return user, client


def test_someone_who_cannot_read_the_item_creates_nothing(clients, workspace, normal, knowledge):
    _, client = outsider(workspace)
    response = client.get(knowledge("docs/"), {"address": f"EP-{normal.sequence_id}/spec"})
    assert response.status_code == 404 and not Doc.objects.exists()


@pytest.mark.parametrize("state, status", [("shipped", "closed"), ("gone", "closed"), ("doing", "draft")])
def test_a_spec_created_late_is_closed_when_its_item_is(clients, project, states, knowledge, state, status):
    item = make_issue(project, "Old", state=getattr(states, state))
    response = clients.api_key.get(knowledge("docs/"), {"address": f"EP-{item.sequence_id}/spec"})
    assert response.json()["status"] == status


@pytest.mark.django_db(transaction=True)
def test_two_at_once_leave_one_spec(normal, create_user, workspace):
    items = [make_issue(normal.project, f"Item {i}") for i in range(5)]

    def read():
        return {doc.pk for doc in Reader(create_user, workspace.slug).specs([item.pk for item in items])}

    found = run_in_threads(4, read)
    assert Doc.objects.count() == 5 and all(ids == found[0] and len(ids) == 5 for ids in found)


# the baseline


def test_the_first_started_move_records_the_revision_then_current(project, states):
    item = make_issue(project, "Work")
    tell(item, T0, verb="created")
    before = revise(item, T0 + timedelta(hours=1))
    revise(item, T0 + timedelta(hours=3), "Said after the move, before its row was handled.")
    move(item, states.ready, T0 + timedelta(minutes=90))
    assert spec(item).baseline is None
    move(item, states.doing, T0 + timedelta(hours=2))
    doc = spec(item)
    assert (doc.baseline, doc.baselined_at) == (before, T0 + timedelta(hours=2))


def test_no_later_move_changes_the_baseline(project, states):
    item = make_issue(project, "Work")
    tell(item, T0, verb="created")
    first = revise(item, T0)
    move(item, states.doing, T0 + timedelta(hours=1))
    moves = [states.stuck, states.doing, states.ready, states.doing, states.shipped, states.todo, states.doing]
    for hour, state in enumerate(moves, start=2):
        revise(item, T0 + timedelta(hours=hour), f"Said at {hour}.")
        move(item, state, T0 + timedelta(hours=hour, minutes=30))
        doc = spec(item)
        assert (doc.baseline, doc.baselined_at) == (first, T0 + timedelta(hours=1)), state.group


def test_an_untouched_spec_gets_an_opening_revision(project, states):
    item = make_issue(project, "Work")
    tell(item, T0, verb="created")
    assert not Revision.objects.exists()
    move(item, states.doing, T0 + timedelta(hours=1))
    doc, opening = spec(item), Revision.objects.get()
    assert (doc.baseline, opening.status, opening.operations) == (opening, "applied", [])
    assert (opening.decided_at, opening.issue, opening.address) == (T0 + timedelta(hours=1), item, str(doc.address))


def test_a_proposal_is_not_a_baseline(project, states):
    item = make_issue(project, "Work")
    tell(item, T0, verb="created")
    waiting = revise(item, None)
    Revision.objects.filter(pk=waiting.pk).update(status="proposed")
    move(item, states.doing, T0 + timedelta(hours=1))
    assert spec(item).baseline not in (None, waiting)


def test_an_item_created_in_a_started_state_is_baselined(worker, project, states, v1):
    body = {"name": "New", "state": str(states.doing.id)}
    pk = created(worker.api_key.post(v1("work-items/"), body, format="json"), "id")
    doc = Doc.objects.get(issue_id=pk)
    assert doc.baseline is not None and doc.baselined_at is not None


def test_a_late_created_row_gives_way_to_the_first_move(project, states):
    """The item already moved when its created row is handled, so that row sees it started."""
    item = make_issue(project, "Quick", state=states.doing)
    tell(item, T0, verb="created")
    said = revise(item, T0 + timedelta(minutes=5))
    move(item, states.doing, T0 + timedelta(minutes=10), old=states.todo)
    assert (spec(item).baseline, spec(item).baselined_at) == (said, T0 + timedelta(minutes=10))


@pytest.mark.parametrize("route", ["web", "v1"])
def test_an_intake_accept_into_a_started_state_is_baselined(worker, ways, project, states, url, v1, route):
    State.objects.filter(project=project).update(default=False)
    State.objects.filter(pk=states.doing.pk).update(default=True)
    pk = ways["web intake"]()
    assert Doc.objects.get(issue_id=pk).baseline is None
    entry = IntakeIssue.objects.get(issue_id=pk)
    client, path = (worker.session, url) if route == "web" else (worker.api_key, v1)
    assert entry.status != 1
    created(client.patch(path(f"intake-issues/{pk}/"), {"status": 1}, format="json"))
    assert Issue.objects.get(pk=pk).state == states.doing
    doc = Doc.objects.get(issue_id=pk)
    assert doc.baseline is not None and doc.baselined_at is not None


@pytest.mark.parametrize("route", ["web", "v1"])
def test_a_move_over_the_api_is_baselined(worker, normal, states, url, v1, route):
    client, path = (worker.session, url("issues/")) if route == "web" else (worker.api_key, v1("work-items/"))
    key = "state_id" if route == "web" else "state"
    response = client.patch(f"{path}{normal.id}/", {key: str(states.doing.id)}, format="json")
    assert response.status_code in (200, 204), response.content
    assert spec(normal).baseline is not None


def test_a_step_that_moves_the_item_is_baselined(worker, normal, states, v1, django_capture_on_commit_callbacks):
    detail = f"on done: state={states.doing.name}"
    path = v1(f"work-items/{normal.id}/steps/")
    step = created(worker.api_key.post(path, {"title": "Plan", "detail": detail}, format="json"), "id")
    with django_capture_on_commit_callbacks(execute=True):
        created(worker.api_key.patch(f"{path}{step}/", {"status": "done"}, format="json"))
    normal.refresh_from_db()
    assert normal.state == states.doing
    assert spec(normal).baseline is not None


def test_a_failure_here_does_not_break_the_write(normal, states):
    with mock.patch.object(specs, "ensure", side_effect=RuntimeError("no")):
        row = move(normal, states.doing, T0)
    assert IssueActivity.objects.filter(pk=row.pk).exists() and not Doc.objects.exists()


# closing


@pytest.mark.parametrize("end", ["shipped", "gone"])
def test_a_spec_closes_with_its_item_and_reopens_with_it(normal, states, end):
    move(normal, states.doing, T0)
    baseline = spec(normal).baseline
    move(normal, getattr(states, end), T0 + timedelta(hours=1))
    assert spec(normal).status == "closed"
    move(normal, states.ready, T0 + timedelta(hours=2))
    assert (spec(normal).status, spec(normal).baseline) == ("draft", baseline)


def test_a_row_with_no_old_state_closes_it_too(normal, states):
    tell(normal, T0, verb="created")
    move(normal, states.shipped, T0, old=None)
    assert spec(normal).status == "closed"


def test_a_closed_spec_leaves_what_holds_now_but_still_opens(clients, normal, states, v1, knowledge):
    tell(normal, T0, verb="created")
    revise(normal, T0, "needle here")
    get, address = clients.api_key.get, f"EP-{normal.sequence_id}/spec"
    assert len(results(get(knowledge("entries/"), {"search": "needle"}))) == 1
    move(normal, states.shipped, T0)
    assert results(get(knowledge("entries/"), {"search": "needle"})) == []
    assert get(knowledge("docs/"), {"address": address}).json()["status"] == "closed"
    assert get(knowledge("entries/"), {"address": f"{address}#B1"}).json()["body"] == "needle here"
    item = get(v1(f"work-items/{normal.id}/"), {"fields": "spec"}).json()
    assert item["spec"]["status"] == "closed" and len(item["spec"]["entries"]) == 1
    path = f"/api/v1/workspaces/{normal.workspace.slug}/work-items/search/"
    found = get(path, {"search": "needle"}).json()["issues"]
    assert [(row["id"], row["matched"]) for row in found] == [(str(normal.id), "spec")]


# fields=spec


@pytest.fixture
def reads(clients, workspace, normal, v1):
    """The three routes, each giving the one item."""
    by_key = f"/api/v1/workspaces/{workspace.slug}/work-items/EP-{normal.sequence_id}/"

    def one(path):
        def read(fields=None):
            response = clients.api_key.get(path, {"fields": fields} if fields else {})
            assert response.status_code == 200, response.content
            data = response.json()
            return data["results"][0] if "results" in data else data

        return read

    return {"detail": one(v1(f"work-items/{normal.id}/")), "key": one(by_key), "list": one(v1("work-items/"))}


@pytest.mark.parametrize("route", ["detail", "key", "list"])
def test_fields_spec_gives_the_doc(reads, clients, normal, knowledge, route, create_user):
    CustomProperty.objects.create(
        project=normal.project, workspace=normal.workspace, key="repo", name="repo", type="text", created_by=create_user
    )
    read = reads[route]
    assert "spec" not in read() and "spec" not in read("id,name") and not Doc.objects.exists()
    assert set(read("spec")) >= {"spec"}
    revise(normal, T0)
    shown = clients.api_key.get(knowledge("docs/"), {"address": f"EP-{normal.sequence_id}/spec"}).json()
    assert len(shown["entries"]) == 1 and read("spec")["spec"] == shown
    assert read("name,spec") == {"name": "Normal one", "spec": shown}
    mixed = read("id,spec,custom_fields")
    assert mixed["spec"] == shown and mixed["id"] == str(normal.id) and "custom_fields" in mixed
    if route != "list":
        assert read("steps,spec")["spec"] == shown and "steps" in read("steps,spec")


def test_a_page_of_specs_takes_the_same_queries_whatever_its_size(clients, project, v1):
    def count():
        with CaptureQueriesContext(connection) as queries:
            rows = results(clients.api_key.get(v1("work-items/"), {"fields": "id,spec"}))
        return len(rows), len(queries)

    def add(number):
        for i in range(number):
            item = make_issue(project, f"Item {i}")
            tell(item, T0, verb="created")
            revise(item, T0)

    add(2)
    count()  # warm what is cached
    few, first = count()
    add(8)
    many, second = count()
    assert (few, many) == (2, 10) and first == second


def test_a_guest_sees_no_spec_they_may_not_read(workspace, project, normal, v1):
    project.guest_view_all_features = False
    project.save()
    user, client = outsider(workspace, "guest")
    ProjectMember.objects.create(project=project, member=user, role=5, is_active=True)
    response = client.get(v1("work-items/"), {"fields": "id,spec"})
    assert response.status_code == 200, response.content
    assert results(response) == [{"id": str(normal.id), "spec": None}]
    assert not Doc.objects.exists()


def test_asking_for_a_spec_reads_the_primary(clients, normal, v1):
    with mock.patch("plane.ext.knowledge.item_reads.set_use_read_replica") as switch:
        clients.api_key.get(v1(f"work-items/{normal.id}/"), {"fields": "name"})
        assert not switch.called
        clients.api_key.get(v1(f"work-items/{normal.id}/"), {"fields": "spec"})
    switch.assert_called_once_with(False)
