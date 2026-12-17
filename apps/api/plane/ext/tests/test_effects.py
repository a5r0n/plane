# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
from unittest import mock

import pytest
from celery.signals import before_task_publish
from django.utils import timezone

from plane.bgtasks.issue_activities_task import issue_activity
from plane.db.models import (
    IssueActivity,
    IssueAssignee,
    IssueComment,
    IssueRelation,
    ProjectMember,
    State,
    User,
    WorkspaceMember,
)
from plane.ext.effects import config
from plane.ext.effects import core as effects
from plane.ext.models import ActivityProvenance, WorkItemStep
from plane.ext.provenance import record_provenance
from plane.ext.tests.conftest import make_issue, make_project

AGENT = {"HTTP_X_CLIENT_AGENT": "pilot"}


# parsing


@pytest.mark.unit
@pytest.mark.parametrize(
    "text, expected",
    [
        ("state=In Progress assign=next", [("state", "In Progress"), ("assign", "next")]),
        (
            "comment state=In Progress assign=previous",
            [("comment", None), ("state", "In Progress"), ("assign", "previous")],
        ),
        ("assign=Dana Levi comment", [("assign", "Dana Levi"), ("comment", None)]),
        ("baseline state=In Progress", [("baseline", None), ("state", "In Progress")]),
        (
            "state=In Progress baseline=design assign=next",
            [("state", "In Progress"), ("baseline", "design"), ("assign", "next")],
        ),
        ("", []),
    ],
)
def test_parse_effects(text, expected):
    assert effects.parse_effects(text) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "text, error",
    [
        ("label=x", "unknown effect 'label=x'"),
        ("comment loudly", "unknown effect 'loudly'"),
        ("state=", "state= needs a value"),
        ("comment=yes", "unknown effect 'comment=yes'"),
    ],
)
def test_parse_effects_refuses(text, error):
    with pytest.raises(effects.EffectError, match=error):
        effects.parse_effects(text)


@pytest.mark.unit
def test_parse_actions():
    assert effects.parse_actions("Approve=done, Request changes=failed, Ship it=done+note") == [
        {"label": "Approve", "outcome": "done", "note": False},
        {"label": "Request changes", "outcome": "failed", "note": True},  # failed always asks for a note
        {"label": "Ship it", "outcome": "done", "note": True},
    ]


@pytest.mark.unit
@pytest.mark.parametrize(
    "text, error",
    [
        ("Approve", "not Label=outcome"),
        ("Approve=skipped", "outcome must be done or failed"),
        ("Approve=done+loud", "only \\+note"),
        ("Go=done, Go=failed", "two actions"),
    ],
)
def test_parse_actions_refuses(text, error):
    with pytest.raises(effects.EffectError, match=error):
        effects.parse_actions(text)


@pytest.mark.unit
def test_parse_reads_lines_and_leaves_prose():
    detail = "Check the plan.\non main: run the tests\nactions: Approve=done\non done: assign=next\nOn failed: shout"
    assert effects.parse(detail) == {
        "actions": [{"label": "Approve", "outcome": "done", "note": False}],
        "done": [("assign", "next")],
    }
    with pytest.raises(effects.EffectError, match="unknown outcome"):
        effects.parse("on skipped: state=Todo")
    with pytest.raises(effects.EffectError, match="one on done line"):
        effects.parse("on done: comment\non done: assign=next")


@pytest.mark.unit
def test_finishes():
    old = [{"id": "a", "status": "pending"}, {"id": "b", "status": "failed"}, {"id": "c", "status": "pending"}]
    new = [{"id": "a", "status": "done"}, {"id": "b", "status": "done"}, {"id": "c", "status": "skipped"}]
    assert effects.finishes(old, new) == [("a", "done"), ("b", "done")]
    assert effects.finishes({"id": "a", "status": "failed"}, {"id": "a", "status": "failed"}) == []
    assert effects.finishes({"id": "a", "status": "done"}, {"id": "a", "status": "pending"}) == []
    assert effects.finishes(None, {"id": "a", "status": "done"}) == []  # created done is not a finish


# fixtures


@pytest.fixture
def project(db, workspace, create_user):
    project = make_project(workspace, create_user, "Effects", "FX")
    for name, group in (("In Progress", "started"), ("In Review", "started"), ("On Hold", "backlog")):
        State.objects.create(name=name, project=project, workspace=workspace, group=group)
    State.objects.create(name="Done", project=project, workspace=workspace, group="completed")
    State.objects.create(name="Cancelled", project=project, workspace=workspace, group="cancelled")
    return project


def state(project, name):
    return State.objects.get(project=project, name=name)


@pytest.fixture
def agent(project):
    user = User.objects.create(email="agent@example.com", display_name="pilot-bot", username="pilot-bot")
    WorkspaceMember.objects.create(workspace=project.workspace, member=user, role=15)
    ProjectMember.objects.create(project=project, member=user, role=15, is_active=True)
    return user


@pytest.fixture
def item(project, create_user):
    issue = make_issue(project, "Ship it", state=state(project, "In Review"))
    IssueAssignee.objects.create(issue=issue, assignee=create_user, project=project, workspace=project.workspace)
    return issue


@pytest.fixture
def people(tmp_path, monkeypatch, create_user):
    """Defaults on: the test user is the one configured person."""

    def write(**extra):
        path = tmp_path / "effects.json"
        path.write_text(json.dumps({"people": [str(create_user.id)], **extra}))
        monkeypatch.setenv(config.ENV, str(path))
        config._load.cache_clear()

    write()
    yield write
    config._load.cache_clear()


@pytest.fixture
def tasks():
    """issue_activity runs for real, through the publish handler, as a worker would run it."""
    sent = []

    def publish(*args, kwargs=None, headers=None, **options):
        headers = dict(headers or {})
        before_task_publish.send(sender=issue_activity.name, headers=headers, body=None)
        sent.append((kwargs, headers))
        issue_activity.apply(kwargs=kwargs, headers=headers)

    with (
        mock.patch.object(issue_activity, "apply_async", side_effect=publish),
        mock.patch("plane.ext.steps.webhook_activity.delay"),
    ):
        yield sent


@pytest.fixture
def client(clients, tasks):
    return clients.api_key


def steps_url(issue, tail=""):
    return f"/api/v1/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/work-items/{issue.id}/steps/{tail}"


def set_path(client, issue, steps, **headers):
    return client.post(steps_url(issue, "set-path/"), {"steps": steps}, format="json", **headers)


def path(issue):
    return list(WorkItemStep.objects.filter(issue=issue).order_by(*WorkItemStep.ORDER))


def assignees(issue):
    return sorted(str(i) for i in IssueAssignee.objects.filter(issue=issue).values_list("assignee_id", flat=True))


def fresh(issue):
    issue.refresh_from_db()
    return issue


def approval_path(client, item, owner, agent, **first):
    response = set_path(
        client,
        item,
        [
            {"title": "Plan", "actor": str(agent.id), "status": "done"},
            {"title": "Approve plan", "actor": str(owner.id), **first},
            {"title": "Build", "actor": str(agent.id)},
        ],
    )
    assert response.status_code == 200, response.data
    return path(item)


def press(client, item, step, **body):
    return client.patch(steps_url(item, f"{step.id}/"), body, format="json")


def rows(item, field):
    return IssueActivity.objects.filter(issue=item, field=field).order_by("created_at")


# validation on write


@pytest.mark.django_db
class TestValidation:
    @pytest.mark.parametrize(
        "detail, error",
        [
            ("on done: label=x", "unknown effect"),
            ("on done: state=Shipping", "no such state"),
            ("on failed: assign=nobody-here", "not next, previous or a member"),
            ("on maybe: state=Done", "unknown outcome"),
            ("actions: Approve=skipped", "outcome must be done or failed"),
        ],
    )
    def test_bad_lines_are_refused(self, client, item, detail, error):
        response = client.post(steps_url(item), {"title": "x", "detail": detail}, format="json")
        assert response.status_code == 400
        assert error in json.dumps(response.data)

    def test_good_lines_by_name_and_member(self, client, item, agent):
        detail = "actions: Ship=done+note\non done: state=in progress assign=pilot-bot comment"
        response = client.post(steps_url(item), {"title": "x", "detail": detail}, format="json")
        assert response.status_code == 201, response.data
        assert response.data["actions"] == [{"label": "Ship", "outcome": "done", "note": True}]

    def test_a_resent_bad_detail_is_kept(self, client, item):
        step = WorkItemStep.objects.create(
            issue=item, project=item.project, workspace=item.workspace, title="old", detail="on done: state=Gone"
        )
        response = set_path(client, item, [{"id": str(step.id), "title": "old", "detail": "on done: state=Gone"}])
        assert response.status_code == 200, response.data

    def test_set_path_refuses_a_bad_entry(self, client, item):
        response = set_path(client, item, [{"title": "a"}, {"title": "b", "detail": "on done: state=Nope"}])
        assert response.status_code == 400
        assert "1" in response.data["steps"]


# buttons and defaults


@pytest.mark.django_db
class TestActions:
    def test_no_lines_no_people_no_buttons(self, client, item, create_user):
        response = client.post(steps_url(item), {"title": "x", "actor": str(create_user.id)}, format="json")
        assert response.data["actions"] == []

    def test_defaults_for_a_person(self, client, item, create_user, agent, people):
        steps = client.get(steps_url(item)).data
        assert steps == []
        mine = client.post(steps_url(item), {"title": "Approve", "actor": str(create_user.id)}, format="json").data
        theirs = client.post(steps_url(item), {"title": "Build", "actor": str(agent.id)}, format="json").data
        assert [a["label"] for a in mine["actions"]] == ["Approve", "Request changes"]
        assert theirs["actions"] == []

    def test_own_line_overrides_the_default(self, client, item, create_user, people):
        body = {"title": "Merge", "actor": str(create_user.id), "detail": "actions: Merge it=done"}
        data = client.post(steps_url(item), body, format="json").data
        assert data["actions"] == [{"label": "Merge it", "outcome": "done", "note": False}]

    def test_item_read_carries_actions(self, client, item, create_user, people):
        client.post(steps_url(item), {"title": "Approve", "actor": str(create_user.id)}, format="json")
        url = f"/api/v1/workspaces/{item.workspace.slug}/projects/{item.project_id}/work-items/{item.id}/"
        data = client.get(url, {"fields": "current_step"}).data
        assert [a["label"] for a in data["current_step"]["actions"]] == ["Approve", "Request changes"]

    def test_a_read_carries_the_whole_detail_and_its_effects(self, client, item, create_user, agent, people):
        detail = f"Merge it.\non done: assign=next\non failed: comment assign={agent.id}"
        body = {"title": "Merge", "actor": str(create_user.id), "detail": detail}
        data = client.post(steps_url(item), body, format="json").data
        assert data["detail"] == detail
        assert data["effects"] == {
            "done": [{"effect": "assign", "value": "next"}],
            "failed": [{"effect": "comment", "value": None}, {"effect": "assign", "value": str(agent.id)}],
        }
        mine = client.post(steps_url(item), {"title": "Approve", "actor": str(create_user.id)}, format="json").data
        assert {"effect": "assign", "value": "next"} in mine["effects"]["done"]  # the person defaults
        theirs = client.post(steps_url(item), {"title": "Build", "actor": str(agent.id)}, format="json").data
        assert theirs["effects"] == {"done": [], "failed": []}

    def test_unknown_button_and_missing_note(self, client, item, create_user, agent, people):
        step = approval_path(client, item, create_user, agent)[1]
        response = press(client, item, step, action="Merge")
        assert response.status_code == 400 and "action" in response.data
        response = press(client, item, step, action="Request changes")
        assert response.status_code == 400 and "note" in response.data
        assert path(item)[1].status == "pending"


# effects on each kind of finish


@pytest.mark.django_db(transaction=False)
class TestEffects:
    def test_approve_moves_the_item_on(
        self, client, item, project, create_user, agent, people, django_capture_on_commit_callbacks
    ):
        step = approval_path(client, item, create_user, agent)[1]
        with django_capture_on_commit_callbacks(execute=True):
            response = press(client, item, step, action="Approve")
        assert response.status_code == 200, response.data
        assert response.data["status"] == "done"
        assert fresh(item).state.name == "In Progress"
        assert assignees(item) == [str(agent.id)]
        state_row = rows(item, "state").get()
        assert (state_row.actor_id, state_row.new_value) == (create_user.id, "In Progress")
        assert rows(item, "assignees").filter(new_value="pilot-bot").exists()
        prov = ActivityProvenance.objects.get(activity=state_row)
        assert prov.client_agent == "effect:button:Approve"
        assert rows(item, "step").count() == 2  # set-path, then the press

    def test_a_press_stores_the_button_label_as_the_step_rows_agent(
        self, client, item, create_user, agent, people, django_capture_on_commit_callbacks
    ):
        step = approval_path(client, item, create_user, agent)[1]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"action": "Approve"}, format="json", **AGENT)
        step_row = rows(item, "step").last()
        assert ActivityProvenance.objects.get(activity=step_row).client_agent == "button:Approve"
        state_row = rows(item, "state").get()
        assert ActivityProvenance.objects.get(activity=state_row).client_agent == "effect:button:Approve"

    def test_a_plain_finish_keeps_the_request_agent(self, client, item, agent, django_capture_on_commit_callbacks):
        set_path(client, item, [{"title": "Build"}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json", **AGENT)
        assert ActivityProvenance.objects.get(activity=rows(item, "step").last()).client_agent == "pilot"

    def test_request_changes_comments_and_goes_back(
        self, client, item, create_user, agent, people, django_capture_on_commit_callbacks
    ):
        step = approval_path(client, item, create_user, agent)[1]
        with django_capture_on_commit_callbacks(execute=True):
            press(client, item, step, action="Request changes", note="Split the migration out")
        assert path(item)[1].status == "failed"
        comment = IssueComment.objects.get(issue=item)
        assert comment.actor_id == create_user.id
        assert "Split the migration out" in comment.comment_html
        assert rows(item, "comment").get().actor_id == create_user.id
        assert fresh(item).state.name == "In Progress"
        assert assignees(item) == [str(agent.id)]  # previous: the Plan step's actor

    def test_an_agent_finish_runs_the_step_lines(self, client, item, agent, django_capture_on_commit_callbacks):
        set_path(client, item, [{"title": "Build", "detail": "on done: state=Done assign=pilot-bot"}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json", **AGENT)
        assert fresh(item).state.name == "Done"
        assert assignees(item) == [str(agent.id)]  # the guard is read once, before the first effect
        prov = ActivityProvenance.objects.get(activity=rows(item, "state").get())
        assert prov.client_agent == "effect:pilot"

    def test_a_wait_finish_runs_its_effects(self, client, item, project, agent, django_capture_on_commit_callbacks):
        blocker = make_issue(project, "blocker", state=state(project, "Done"))
        IssueRelation.objects.create(
            issue=item, related_issue=blocker, relation_type="blocked_by", project=project, workspace=item.workspace
        )
        with django_capture_on_commit_callbacks(execute=True):
            set_path(client, item, [{"title": "children", "detail": "wait: children\non done: assign=pilot-bot"}])
        assert path(item)[0].status == "done"
        assert assignees(item) == [str(agent.id)]
        prov = ActivityProvenance.objects.get(activity=rows(item, "assignees").filter(new_value="pilot-bot").get())
        assert prov.client_agent == "effect:wait:children"

    def test_steps_without_lines_change_nothing(
        self, client, item, create_user, tasks, django_capture_on_commit_callbacks
    ):
        set_path(client, item, [{"title": "Build", "actor": str(create_user.id)}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
        assert tasks == []
        assert fresh(item).state.name == "In Review"
        assert rows(item, "state").count() == 0

    @pytest.mark.parametrize("held", ["On Hold", "Done", "Cancelled"])
    def test_held_items_are_never_changed(
        self, client, item, project, create_user, agent, people, held, django_capture_on_commit_callbacks
    ):
        step = approval_path(client, item, create_user, agent)[1]
        item.state = state(project, held)
        item.save()
        with django_capture_on_commit_callbacks(execute=True):
            response = press(client, item, step, action="Approve")
        assert response.data["status"] == "done"  # the step still finishes
        assert fresh(item).state.name == held
        assert assignees(item) == [str(create_user.id)]

    def test_a_failing_effect_keeps_the_finish_and_the_rest(
        self, client, item, project, agent, django_capture_on_commit_callbacks
    ):
        set_path(client, item, [{"title": "Build", "detail": "on done: state=In Progress assign=pilot-bot"}])
        step = path(item)[0]
        with mock.patch("plane.ext.effects.plugins.State.apply", side_effect=RuntimeError("boom")):
            with django_capture_on_commit_callbacks(execute=True):
                response = client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
        assert response.status_code == 200
        assert path(item)[0].status == "done"
        assert fresh(item).state.name == "In Review"
        assert assignees(item) == [str(agent.id)]

    def test_a_state_gone_since_the_write_is_skipped(
        self, client, item, project, agent, django_capture_on_commit_callbacks
    ):
        set_path(client, item, [{"title": "Build", "detail": "on done: state=On Hold assign=pilot-bot"}])
        state(project, "On Hold").delete()
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
        assert assignees(item) == [str(agent.id)]

    def test_no_next_actor_skips_assign(self, client, item, create_user, django_capture_on_commit_callbacks):
        set_path(client, item, [{"title": "Last", "detail": "on done: assign=next"}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
        assert assignees(item) == [str(create_user.id)]

    def test_a_retry_is_not_a_finish(self, client, item, agent, create_user, django_capture_on_commit_callbacks):
        set_path(
            client, item, [{"title": "Build", "status": "failed", "note": "x", "detail": "on failed: assign=pilot-bot"}]
        )
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "pending"}, format="json")
            client.patch(steps_url(item, f"{step.id}/"), {"note": "y"}, format="json")
        assert assignees(item) == [str(create_user.id)]


# chains


def umbrella(client, project, child):
    parent = make_issue(project, "Umbrella", state=state(project, "In Progress"))
    IssueRelation.objects.create(
        issue=parent, related_issue=child, relation_type="blocked_by", project=project, workspace=project.workspace
    )
    set_path(client, parent, [{"title": "children", "detail": "wait: children\non done: assign=pilot-bot"}])
    return parent


@pytest.mark.django_db
class TestChains:
    def test_an_effect_finishes_a_parent_wait_and_its_effects_run(
        self, client, item, project, agent, people, django_capture_on_commit_callbacks
    ):
        parent = umbrella(client, project, item)
        set_path(client, item, [{"title": "Ship", "detail": "on done: state=Done"}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
        assert fresh(item).state.name == "Done"
        assert path(parent)[0].status == "done"
        assert assignees(parent) == [str(agent.id)]
        row = rows(parent, "assignees").filter(new_value="pilot-bot").get()
        assert ActivityProvenance.objects.get(activity=row).client_agent == "effect:wait:children"

    def test_the_hop_cap_stops_the_ripple(
        self, client, item, project, agent, people, django_capture_on_commit_callbacks
    ):
        people(max_hops=1)
        parent = umbrella(client, project, item)
        set_path(client, item, [{"title": "Ship", "detail": "on done: state=Done"}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
        assert fresh(item).state.name == "Done"  # hop 0 ran
        assert path(parent)[0].status == "done"  # the wait still finishes
        assert assignees(parent) == []  # its effects were one hop too deep

    def test_the_header_carries_the_hop(self, client, item, tasks, django_capture_on_commit_callbacks):
        set_path(client, item, [{"title": "Ship", "detail": "on done: state=Done"}])
        step = path(item)[0]
        with django_capture_on_commit_callbacks(execute=True):
            client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json", **AGENT)
        ((kwargs, headers),) = tasks
        assert headers["squadron_provenance"]["hop"] == 1
        assert headers["squadron_provenance"]["agent"] == "effect:pilot"


@pytest.mark.django_db
@pytest.mark.parametrize("hop, runs", [(4, True), (5, False), (6, False)])
def test_a_task_row_at_the_cap_runs_no_effects(item, project, agent, people, hop, runs):
    """Rows carrying a hop from the header: a wait they finish runs effects only below the cap of 5."""
    people(max_hops=5)
    WorkItemStep.objects.create(
        issue=item,
        project=project,
        workspace=item.workspace,
        title="children",
        detail="wait: children\non done: assign=pilot-bot",
        sort_order=1000,
    )
    blocker = make_issue(project, "b", state=state(project, "Done"))
    IssueRelation.objects.create(
        issue=item, related_issue=blocker, relation_type="blocked_by", project=project, workspace=item.workspace
    )
    row = IssueActivity.objects.create(
        issue=item,
        project=project,
        workspace=item.workspace,
        field="blocked_by",
        verb="updated",
        epoch=int(timezone.now().timestamp()),
    )
    header = {"channel": "api", "token": None, "session": "", "agent": "effect:x", "hop": hop}
    with mock.patch("plane.ext.provenance.task_provenance", return_value=header):
        record_provenance([row])
    assert path(item)[0].status == "done"
    assert (str(agent.id) in assignees(item)) is runs


@pytest.mark.django_db
def test_the_effect_header_survives_a_real_publish(item):
    """apply_async with a header: the publish handler keeps it and the broker message carries it."""
    from plane.ext.provenance import HEADER

    header = {"channel": "app", "token": None, "session": "", "agent": "effect:button:Go", "hop": 2}
    seen = []
    before_task_publish.connect(lambda headers=None, **k: seen.append(dict(headers or {})), weak=False)
    with mock.patch("kombu.messaging.Producer.publish") as publish:
        kwargs = {
            "type": "issue.activity.updated",
            "requested_data": "{}",
            "current_instance": "{}",
            "issue_id": str(item.id),
            "actor_id": str(item.created_by_id),
            "project_id": str(item.project_id),
            "epoch": 0,
        }
        issue_activity.apply_async(kwargs=kwargs, headers={HEADER: header})
    assert seen[-1][HEADER] == header
    assert publish.call_args.kwargs["headers"][HEADER] == header


@pytest.mark.django_db
def test_assign_next_skips_someone_outside_the_project(
    client, item, project, create_user, django_capture_on_commit_callbacks
):
    outsider = User.objects.create(email="out@example.com", display_name="out", username="out")
    WorkspaceMember.objects.create(workspace=project.workspace, member=outsider, role=15)
    set_path(
        client, item, [{"title": "Build", "detail": "on done: assign=next"}, {"title": "x", "actor": str(outsider.id)}]
    )
    step = path(item)[0]
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(steps_url(item, f"{step.id}/"), {"status": "done"}, format="json")
    assert assignees(item) == [str(create_user.id)]


@pytest.mark.django_db
def test_session_routes_read_and_press(
    clients, tasks, item, create_user, agent, people, django_capture_on_commit_callbacks
):
    base = f"/api/workspaces/{item.workspace.slug}/projects/{item.project_id}/issues/{item.id}/steps/"
    session = clients.session
    response = session.post(
        base, {"title": "Plan", "actor": str(agent.id), "detail": "on done: state=In Progress"}, format="json"
    )
    assert response.status_code == 201, response.data
    session.patch(f"{base}{response.data['id']}/", {"status": "done"}, format="json")
    response = session.post(base, {"title": "Approve", "actor": str(create_user.id)}, format="json")
    assert [a["label"] for a in response.data["actions"]] == ["Approve", "Request changes"]
    session.post(base, {"title": "Build", "actor": str(agent.id)}, format="json")
    assert [a["label"] for a in session.get(base).data[1]["actions"]] == ["Approve", "Request changes"]
    with django_capture_on_commit_callbacks(execute=True):
        pressed = session.patch(f"{base}{response.data['id']}/", {"action": "Approve"}, format="json")
    assert (pressed.status_code, pressed.data["status"]) == (200, "done")
    assert assignees(item) == [str(agent.id)]
    row = rows(item, "assignees").filter(new_value="pilot-bot").get()
    prov = ActivityProvenance.objects.get(activity=row)
    assert (prov.channel, prov.client_agent) == ("app", "effect:button:Approve")


# skipped and guest assignees, old notes, presses on finished steps, bad lines kept from before


@pytest.mark.django_db
@pytest.mark.parametrize(
    "rel, first, statuses",
    [("next", 0, ["pending", "skipped", "pending"]), ("previous", 2, ["done", "skipped", "pending"])],
)
def test_assign_passes_over_skipped_steps(
    client, item, create_user, agent, rel, first, statuses, django_capture_on_commit_callbacks
):
    actors = [agent, create_user, agent]
    outcome = "done" if rel == "next" else "failed"
    entries = [{"title": f"s{i}", "actor": str(a.id), "status": s} for i, (a, s) in enumerate(zip(actors, statuses))]
    entries[first]["detail"] = f"on {outcome}: assign={rel}"
    set_path(client, item, entries)
    body = {"status": outcome, **({"note": "broke"} if outcome == "failed" else {})}
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(steps_url(item, f"{path(item)[first].id}/"), body, format="json")
    assert assignees(item) == [str(agent.id)]  # not the skipped step's actor


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["pending", "done", "skipped"])
def test_a_plain_step_keeps_its_failure_note(client, item, status):
    set_path(client, item, [{"title": "Build", "status": "failed", "note": "tests broke"}])
    client.patch(steps_url(item, f"{path(item)[0].id}/"), {"status": status}, format="json")
    assert (path(item)[0].status, path(item)[0].note) == (status, "tests broke")


@pytest.mark.django_db
@pytest.mark.parametrize(
    "before",
    [
        {"status": "failed", "note": "old failure"},
        {"status": "done", "note": "old done"},
        {"status": "skipped", "note": "old skip"},
    ],
)
def test_comment_posts_only_the_finishing_note(client, item, before, django_capture_on_commit_callbacks):
    set_path(client, item, [{"title": "Build", "detail": "on done: comment", **before}])
    url = steps_url(item, f"{path(item)[0].id}/")
    if before["status"] != "failed":
        client.patch(url, {"status": "pending"}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(url, {"status": "done"}, format="json")
    assert not IssueComment.objects.filter(issue=item).exists()
    client.patch(url, {"status": "pending"}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(url, {"status": "done", "note": "shipped"}, format="json")
    assert ["shipped" in c.comment_html for c in IssueComment.objects.filter(issue=item)] == [True]


@pytest.mark.django_db
def test_the_same_note_sent_again_is_posted_again(
    client, item, create_user, agent, people, django_capture_on_commit_callbacks
):
    step = approval_path(client, item, create_user, agent)[1]
    with django_capture_on_commit_callbacks(execute=True):
        press(client, item, step, action="Request changes", note="Split it")
    client.patch(steps_url(item, f"{step.id}/"), {"status": "pending"}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        response = press(client, item, step, action="Request changes", note="Split it")
    assert (response.status_code, response.data["status"]) == (200, "failed")
    assert IssueComment.objects.filter(issue=item).count() == 2
    # set-path resends the old note, so it isn't the finisher's
    set_path(client, item, [{"title": "Last", "status": "failed", "note": "old", "detail": "on done: comment"}])
    last = path(item)[0]
    client.patch(steps_url(item, f"{last.id}/"), {"status": "pending"}, format="json")
    with django_capture_on_commit_callbacks(execute=True):
        set_path(client, item, [{"id": str(last.id), "title": "Last", "status": "done", "note": "old"}])
    assert IssueComment.objects.filter(issue=item).count() == 2


@pytest.mark.django_db
@pytest.mark.parametrize(
    "first", [{"status": "done"}, {"status": "skipped"}, {"status": "failed", "note": "changes asked"}]
)
def test_a_press_needs_a_pending_step(client, item, create_user, agent, people, tasks, first):
    step = approval_path(client, item, create_user, agent, **first)[1]
    response = press(client, item, step, action="Request changes", note="stale tab")
    assert response.status_code == 400 and "already" in json.dumps(response.data["action"])
    after = path(item)[1]
    assert (after.status, after.note) == (first["status"], first.get("note", ""))
    assert not IssueComment.objects.filter(issue=item).exists()


@pytest.fixture
def guest(project):
    user = User.objects.create(email="guest@example.com", display_name="guest", username="guest")
    WorkspaceMember.objects.create(workspace=project.workspace, member=user, role=5)
    ProjectMember.objects.create(project=project, member=user, role=5, is_active=True)
    return user


@pytest.mark.django_db
def test_a_guest_is_never_assigned(client, item, create_user, agent, guest, django_capture_on_commit_callbacks):
    response = client.post(steps_url(item), {"title": "x", "detail": "on done: assign=guest"}, format="json")
    assert response.status_code == 400 and "not next, previous or a member" in json.dumps(response.data)
    set_path(
        client,
        item,
        [{"title": "Build", "detail": "on done: assign=next"}, {"title": "Look", "actor": str(guest.id)}],
    )
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(steps_url(item, f"{path(item)[0].id}/"), {"status": "done"}, format="json")
    assert assignees(item) == [str(create_user.id)]
    # made a guest after the line was written
    set_path(client, item, [{"title": "Ship", "detail": "on done: assign=pilot-bot"}])
    ProjectMember.objects.filter(project=item.project, member=agent).update(role=5)
    with django_capture_on_commit_callbacks(execute=True):
        client.patch(steps_url(item, f"{path(item)[0].id}/"), {"status": "done"}, format="json")
    assert assignees(item) == [str(create_user.id)]


@pytest.mark.unit
def test_parse_not_strict_drops_only_the_bad_line():
    detail = "actions: Ship=done\non done: label=x\non failed: comment"
    with pytest.raises(effects.EffectError):
        effects.parse(detail)
    assert effects.parse(detail, strict=False) == {
        "actions": [{"label": "Ship", "outcome": "done", "note": False}],
        "failed": [("comment", None)],
    }


@pytest.mark.django_db
def test_one_bad_own_line_keeps_the_rest_over_the_defaults(create_user, people):
    detail = "on done: state=Review\non maybe: state=Done"  # an older line validation would refuse now
    resolved = effects.resolve(detail, create_user.id)
    assert resolved["done"] == [("state", "Review")]
    assert [a["label"] for a in resolved["actions"]] == ["Approve", "Request changes"]
